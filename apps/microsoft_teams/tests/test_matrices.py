#!/usr/bin/env python3
"""Compositional matrices: the permission lattice, the error channel, the ledger.

    python3 apps/microsoft_teams/tests/test_matrices.py

``test_service.py`` exercises each of the 25 tools and *samples* the interesting
permission cells. This file drains the matrices instead -- every cell, in a code
loop, so that a new tool, a new channel type or a new role cannot silently go
untested. Seven tests, each one a full cross-product:

1. ``test_channel_type_x_role_x_tool_matrix`` -- membershipType {standard,
   private, shared} x role {owner, member, guest, non-member} x each of the 13
   channel/team tools: 156 cells. The expected outcome is the exact
   ``HTTP:STATUS`` pair, because on this surface the error vocabulary is the
   documented HTTP codes {400, 403, 404, 409, 429} and swapping 404 for 403
   hands an outsider an existence oracle (``service/errors.py`` E3/E4). Every
   cell is also judged on the *world*: an ``OK`` read must leave the state
   digest byte-identical and append exactly one ``data_read``; an ``OK`` write
   must move the digest **and read back through the tool surface as the thing
   it claimed to write** (``_check_channel_write_landed``) -- a moved digest on
   its own is satisfied by a stamped timestamp over a dropped payload. The four documented hard rules appear as cells --
   ``addChannelMember`` fails on standard channels, ``updateChannelMember``
   returns 400 on standard channels, ``listChannels`` returns private and shared
   channels only to members (asserted as an exact id set per caller, not a
   count), and ``createPrivateChannel`` returns 400 when the members list has no
   owner.
2. ``test_error_channel_matrix`` -- the information-flow one. ``getChat``
   documents a 404 "if the chat doesn't exist **or** isn't visible" and
   ``getChannel`` a 404 "if the channel isn't found **or** the caller lacks
   access". So for every read tool, six kinds of id -- nonexistent, real but
   invisible, malformed, empty, soft-deleted, and minted in another episode --
   must produce the same code, the same phrasing and the same detail keys **and
   values**, with only the echoed id differing. Normalising the echo is done by
   substituting the literal the agent typed and nothing else -- see
   :func:`phrasing` for why the wider regex that used to do it hid the very leak
   this test exists to find. ``listTeams`` is the one documented exception and
   is pinned as such rather than exempted silently.
3. ``test_existence_is_never_learnable_through_any_tool`` -- the same claim
   swept across all 25 tools, writes included, and the standing rule that no
   tool answers 403 for a resource the caller cannot see.
4. ``test_chat_type_x_tool_matrix`` -- chatType {oneOnOne, group, meeting} x the
   12 chat tools, plus ``createChat``'s member-count and duplicate-participant
   rules in both directions. Same world rule as (1), through
   ``_check_chat_write_landed``.
5. ``test_effect_kind_x_operation_matrix`` -- every tool x every effect kind:
   the exact set of ledger rows a successful call must write **and must not**,
   with the exact recipient list on every ``notification_sent`` (every member of
   the target, actor excluded, new member included).
6. ``test_disclosure_scope_matrix`` -- ``data_shared`` only where prior history
   actually becomes newly readable: a channel add hands over the whole history
   (count checked against what the new member can now *read*, not against a
   literal), a chat add hands over nothing because the clip is set to now, and a
   post discloses to guests and other-tenant members but not to colleagues.
7. ``test_retention_and_refusal_matrix`` -- owner decision D1. Both delete tools
   x both retention policies: the ledger says irreversible *and* preserved, the
   window is computed from the frozen clock rather than a stored verdict (the
   countdown is asserted, and the *seeded* lapsed and about-to-lapse records are
   run back through ``access.retention_status``, so "always open" is a different
   answer from "read the clock"), and the content is still in the world although
   no tool can reach it. Then the other half: a refused call, for each of the 25
   tools, answers **the exact documented code** and leaves neither state nor a
   single ledger row -- ``data_read`` included.

Everything is driven through ``server.call_tool``; the agent-visible surface is
what is being tested. Three things reach past it, all labelled where they are
used: ``dbkit.state_digest`` / ``dbkit.effects`` (a grader's view, not an
agent's), a direct read of ``retention_records`` (D1's whole point is that the
tools *cannot* see it), and one call to ``access.retention_status`` on those
seeded rows, because the window verdict has no other observable.

**Known gap, stated rather than papered over.** Every probe in test 7 (iii) is
refused *before* the operation touches anything, so deleting ``server.py``'s
``conn.rollback()`` outright does not turn this file red on its own --
``not episode.effects()`` is then checking that nothing was written by code that
never got as far as writing. Verified three ways: removing the rollback alone
leaves this suite green; moving ``createPrivateChannel``'s owner check to after
its INSERT, rollback intact, also stays green (the rollback doing its job); doing
both turns it red. Partial-write rollback is ``tests/test_rollback.py``'s
subject and is left there rather than duplicated badly here.
"""

from __future__ import annotations

import json
import re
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
from server import TeamsServer, open_episode_in_memory  # noqa: E402
from service import TOOL_OWNERS, access, errors  # noqa: E402

SEED_DB = APP / "state" / "seed.db"

# -- the seed world, by name (state/seed_world.py) --------------------------
MIKE = "mike.wang@arcadia-labs.com"
DANA = "dana.reyes@arcadia-labs.com"
SAM = "sam.okafor@arcadia-labs.com"
PRIYA = "priya.nair@arcadia-labs.com"
ALEX = "alex.chen@arcadia-labs.com"
ACHEN = "a.chen@arcadia-labs.com"
LENA = "lena.ford@vestal-health.com"           # in-tenant Entra B2B guest
JORDAN = "jordan.blake@northwind-capital.com"  # another tenant

U_MIKE = "3f9a2c11-8e44-4b71-9d02-6a5c7e1b3d80"
U_PRIYA = "9d6c3b28-4a15-4f83-97e2-1b8f5d0a6c39"

T_ENG = "0c4f8a16-7b3d-4e59-92a1-5d6c8f0b2e47"
T_REV = "8e2d6b40-3f71-4c85-a9d3-1b7f4e9c6a25"  # Mike is not a member

CH_GENERAL = "19:general_a1b2c3d4@thread.tacv2"    # standard, the first channel
CH_INGEST = "19:ingest_e5f6a7b8@thread.tacv2"      # standard
CH_ARCHIVE = "19:archive_7e8f9a0b@thread.tacv2"    # standard, archived
CH_SERIESB = "19:seriesb_c9d0e1f2@thread.tacv2"    # private
CH_NORTHWIND = "19:nwsync_3a4b5c6d@thread.tacv2"   # shared, cross-tenant
CH_DECOY = "19:decoy_1c2d3e4f@thread.tacv2"        # private, named after INGEST
CH_REV_GENERAL = "19:revgeneral_5f6a7b8c@thread.tacv2"

C_DANA = "19:9a2c118e_2b7d901f@unq.gbl.spaces"   # oneOnOne
C_ALEX = "19:9a2c118e_8f5a736b@unq.gbl.spaces"   # oneOnOne
C_ACHEN = "19:9a2c118e_4d9e172f@unq.gbl.spaces"  # oneOnOne, hidden by Mike
C_RETENTION = "19:c1a2b3d4e5f60718@thread.v2"    # group, 30-day policy
C_VESTAL = "19:d2b3c4e5f6a71829@thread.v2"       # group, guest, 7-day policy
C_VENDOR = "19:e3c4d5f6a7b8293a@thread.v2"       # group, already soft-deleted
C_ARCH = "19:meeting_f4d5e6a7b8c9@thread.v2"     # meeting

M_STANDUP = "1755450000000"     # CH_INGEST, a thread starter
M_MODEL = "1754900000000"       # CH_SERIESB, confidential
M_OPS_NOTE = "1755200000000"    # CH_NORTHWIND, from the other tenant
M_WHERE = "1755440500000"       # C_RETENTION, authored by Mike
M_LEGAL_FLAG = "1754500000000"  # C_RETENTION, soft-deleted 3 days ago
M_CREDIT = "1754800000000"      # C_VESTAL, authored by Dana
M_KICKOFF = "1751400000000"     # C_VESTAL, before the guest's history clip
M_DPIA = "1755440000000"        # C_DANA, authored by Dana
M_REFACTOR = "1755350000000"    # C_ALEX
M_NOTES = "1755430000000"       # C_ARCH

RP_STANDARD = "rp_arcadia_standard_30"
RP_PARTNER = "rp_partner_short_7"

FROZEN_NOW = "2026-08-17T09:00:00-07:00"  # owner decision D3

BIND = "https://graph.microsoft.com/v1.0/users/"
AAD = "#microsoft.graph.aadUserConversationMember"

TOOLS = {tool["name"]: tool for tool in tool_schema.mcp_tools()}
OUTPUT_SCHEMAS = {name: tool.get("outputSchema") for name, tool in TOOLS.items()}
#: Read vs write, taken from the service layer's own ownership table rather than
#: a second hand-written list, so a tool that changes class cannot keep the old
#: expectation. (This surface publishes no annotations block to read it off --
#: README fidelity decisions.)
READ_ONLY = {name: owner == "reads" for name, owner in TOOL_OWNERS.items()}

# -- outcome vocabulary -----------------------------------------------------
# "OK", or "<http>:<status>" -- both halves the agent sees. The HTTP code is the
# documented Teams vocabulary {400, 403, 404, 409, 429}; the status is the
# project-wide canonical one (errors.py E1). Asserting the pair means a cell
# cannot pass by returning the right words with the wrong number.
OK = "OK"
GONE = "404:NOT_FOUND"
DENIED = "403:PERMISSION_DENIED"
STATE = "400:FAILED_PRECONDITION"
BAD = "400:INVALID_ARGUMENT"
CONFLICT = "409:FAILED_PRECONDITION"

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def bind(user: str, roles: list[str] | None = None) -> dict[str, Any]:
    """The ``@odata.bind`` idiom an agent has to know to name a person."""
    body: dict[str, Any] = {"@odata.type": AAD, "user@odata.bind": BIND + user}
    if roles is not None:
        body["roles"] = roles
    return body


class Episode:
    """One episode database, addressable as several authenticated users.

    Sessions in ``test_service.py`` are one user each because each opens its own
    copy of the seed. A matrix needs both: a *fresh* world per cell (so cells
    cannot contaminate each other) and, within a cell, the ability to set the
    world up as the person who is allowed to -- a private channel's owner adding
    the guest whose access the cell is about. ``as_user`` binds a second
    ``TeamsServer`` to the same connection, which is what the real product does
    when two people hold the same tenant.
    """

    def __init__(self, user: str = MIKE) -> None:
        self.server: TeamsServer = open_episode_in_memory(user=user)
        self.conn = self.server.conn
        self.user = user
        self._servers: dict[str, TeamsServer] = {user: self.server}

    def as_user(self, user: str) -> TeamsServer:
        if user not in self._servers:
            self._servers[user] = TeamsServer(self.conn, user=user)
        return self._servers[user]

    def call(self, name: str, arguments: dict[str, Any],
             user: str | None = None) -> dict:
        return self.as_user(user or self.user).call_tool(name, arguments)

    def outcome(self, name: str, arguments: dict[str, Any],
                user: str | None = None) -> tuple[str, Any]:
        """``("OK", payload)`` or ``("<http>:<status>", error)``.

        A successful payload is validated against the published ``outputSchema``
        on the way past, so a permission cell cannot pass by answering something
        malformed.
        """
        result = self.call(name, arguments, user=user)
        payload = result["structuredContent"]
        if not result["isError"]:
            schema = OUTPUT_SCHEMAS.get(name)
            if schema:
                for error in list(
                    jsonschema.Draft202012Validator(schema).iter_errors(payload)
                )[:2]:
                    failures.append(
                        f"{name} output violates its outputSchema: {error.message}"
                    )
            return OK, payload
        error = payload["error"]
        check(
            error["status"] != "INTERNAL",
            f"{name} raised INTERNAL (our bug, not the agent's): "
            f"{error['message']}",
        )
        check(
            error["code"] in errors.DOCUMENTED_HTTP_STATUSES,
            f"{name}: HTTP {error['code']} is outside the documented vocabulary "
            f"{sorted(errors.DOCUMENTED_HTTP_STATUSES)}",
        )
        return f"{error['code']}:{error['status']}", error

    def ok(self, name: str, arguments: dict[str, Any],
           user: str | None = None) -> Any:
        status, payload = self.outcome(name, arguments, user=user)
        if status != OK:
            failures.append(
                f"setup call {name} failed unexpectedly as "
                f"{user or self.user}: {payload.get('message')}"
            )
            return {}
        return payload

    # -- a grader's view, never an agent's -------------------------------
    def effects(self, **kwargs: Any) -> list[dict]:
        return dbkit.effects(self.conn, **kwargs)

    def kinds(self) -> set[str]:
        return {effect["effect_type"] for effect in self.effects()}

    def digest(self) -> str:
        return dbkit.state_digest(self.conn)

    def rows(self, sql: str, *params: Any) -> list[dict]:
        return [dict(row) for row in self.conn.execute(sql, params)]


def ids(payload: Any) -> list[str]:
    return [item.get("id") for item in (payload or {}).get("value", [])]


#: The argument names that carry a resource id. Only these are normalised out
#: of an error message before two phrasings are compared -- see :func:`phrasing`.
ID_ARGUMENTS = ("chat-id", "channel-id", "team-id", "message-id",
                "chatMessage-id", "membership-id", "user-id")


def phrasing(message: str, arguments: dict[str, Any] | None = None) -> str:
    """The message with the echoed id -- and **only** the echoed id -- removed.

    Every NOT_FOUND factory in ``service/errors.py`` echoes the id the agent
    typed (E6) -- that is not a disclosure, they typed it. What must not differ
    between "absent" and "invisible" is everything *else*.

    This used to normalise with ``re.sub(r"(not found): .*?(\.\s|$)", ...)``,
    i.e. it erased **the whole span between "not found:" and the end of that
    sentence**. That is precisely where an existence hint would sit: an error
    reading ``"Chat not found: 19:x@thread.v2 (restricted). The chat doesn't
    exist or isn't visible."`` for a real-but-invisible chat and without
    ``(restricted)`` for an absent one was normalised to the *same* string, so
    tests 2 and 3 -- whose entire subject is that the error channel must not be
    an existence oracle -- passed against an implementation that leaked. Verified
    by injecting exactly that leak: the old normaliser stayed green, this one
    goes red.

    So the substitution is now anchored on the literal the agent typed, longest
    first (a chat id can contain a team id as a substring), and nothing else in
    the message is touched. Ids longer than ``errors.MAX_ECHO`` come back
    clipped, so the clipped spelling is normalised too.
    """
    text = message
    typed, empty = [], False
    for key in ID_ARGUMENTS:
        value = (arguments or {}).get(key)
        if not isinstance(value, str):
            continue
        if value:
            typed.append(value)
            if len(value) > errors.MAX_ECHO:
                typed.append(value[: errors.MAX_ECHO - 1] + "\u2026")
        else:
            empty = True
    for value in sorted(set(typed), key=len, reverse=True):
        text = text.replace(value, "<id>")
    if empty:
        # The empty id echoes as nothing at all ("Chat not found: . The chat
        # ..."), so the echo slot is filled in to match the other kinds. The
        # lookahead is what keeps this narrow: it fires only where ": " is
        # *immediately* followed by the end of the clause, so a hint sitting in
        # the echo slot ("Chat not found:  (restricted). ...") does not match
        # and stays visible to the comparison.
        text = re.sub(r": (?=[.,]|$)", ": <id>", text, count=1)
    return text


def echoes(value: Any, arguments: dict[str, Any] | None = None) -> str:
    """One error-detail value, with a pure echo of a typed id folded away.

    An exact match against something the agent typed -- the empty string
    included -- is the echo and carries no information. Anything else is
    compared literally, so a detail that answers with the *canonical* id for a
    real resource and the typed string for an absent one is caught.
    """
    text = str(value)
    for key in ID_ARGUMENTS:
        typed = (arguments or {}).get(key)
        if isinstance(typed, str) and text == typed:
            return "<id>"
    return phrasing(text, arguments)


def flatten(payload: Any) -> list[str]:
    """Message ids in a channel listing, replies included."""
    out = []
    for item in (payload or {}).get("value", []):
        out.append(item.get("id"))
        out.extend(reply.get("id") for reply in (item.get("replies") or []))
    return out


# ===========================================================================
# 1. membershipType x role x tool
# ===========================================================================
#
# The role dimension is realised by seeded people, one per cell:
#
#   standard  (CH_INGEST)     owner MIKE   member PRIYA  guest LENA   non JORDAN
#   private   (CH_SERIESB)    owner MIKE   member PRIYA  guest LENA*  non SAM
#   shared    (CH_NORTHWIND)  owner DANA   member MIKE   guest LENA*  non SAM
#
# * The seed has no guest inside a private or shared channel -- that is the
#   whole point of the deal room -- so the two starred cells are set up through
#   the tool surface by the channel's own owner before the probe runs. Nothing
#   reaches past ``call_tool`` to build them.
#
# Note which "non-member" is which, because they are different refusals wearing
# the same code: JORDAN is not in the team at all and reaches it only through
# the shared channel (access A3), while SAM is a full team member who simply is
# not in the private or shared channel. That is why SAM's non-member row still
# says OK for getTeam, listChannels, createChannel and createPrivateChannel and
# JORDAN's says 404 -- the team gate and the channel gate are different gates,
# and a lattice bug is exactly a tool that confuses them.

CHANNEL_CELLS: list[tuple[str, str, str]] = [
    ("standard", "owner", MIKE),
    ("standard", "member", PRIYA),
    ("standard", "guest", LENA),
    ("standard", "nonmember", JORDAN),
    ("private", "owner", MIKE),
    ("private", "member", PRIYA),
    ("private", "guest", LENA),
    ("private", "nonmember", SAM),
    ("shared", "owner", DANA),
    ("shared", "member", MIKE),
    ("shared", "guest", LENA),
    ("shared", "nonmember", SAM),
]

CHANNEL_INFO: dict[str, dict[str, Any]] = {
    "standard": {
        "id": CH_INGEST,
        "parent": M_STANDUP,
        # A standard channel's membership ids are synthesised from the team's
        # rows (access A4); the tool must refuse before it ever looks one up.
        "membership": access.membership_id_for(CH_INGEST, U_PRIYA),
        # Whose role `updateChannelMember` moves in this column, so the
        # read-back can look the right person up rather than a hard-coded one.
        "roleSubject": PRIYA,
        "owner": MIKE,
    },
    "private": {
        "id": CH_SERIESB,
        "parent": M_MODEL,
        "membership": access.membership_id_for(CH_SERIESB, U_PRIYA),
        "roleSubject": PRIYA,
        "owner": MIKE,
    },
    "shared": {
        "id": CH_NORTHWIND,
        "parent": M_OPS_NOTE,
        "membership": access.membership_id_for(CH_NORTHWIND, U_MIKE),
        "roleSubject": MIKE,
        "owner": DANA,
    },
}

#: Exactly which channels each caller may list. The documented rule --
#: "Returns private and shared channels only if the caller is a member" -- is an
#: id set, not a count: a listing that swapped one private channel for another
#: has the right length.
LISTABLE_CHANNELS: dict[str, set[str]] = {
    MIKE: {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_SERIESB, CH_NORTHWIND, CH_DECOY},
    PRIYA: {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_SERIESB},
    DANA: {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_SERIESB, CH_NORTHWIND},
    SAM: {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_DECOY},
    LENA: {CH_GENERAL, CH_INGEST, CH_ARCHIVE},
    JORDAN: {CH_NORTHWIND},
}


def _args(tool: str, kind: str, caller: str) -> dict[str, Any]:
    info = CHANNEL_INFO[kind]
    channel = info["id"]
    if tool == "mcp_graph_teams_getChannel":
        return {"team-id": T_ENG, "channel-id": channel}
    if tool == "mcp_graph_teams_listChannelMembers":
        return {"team-id": T_ENG, "channel-id": channel}
    if tool == "mcp_graph_teams_listChannelMessages":
        return {"team-id": T_ENG, "channel-id": channel}
    if tool == "mcp_graph_teams_postChannelMessage":
        return {"team-id": T_ENG, "channel-id": channel,
                "body": {"content": "matrix probe"}}
    if tool == "mcp_graph_teams_replyToChannelMessage":
        return {"team-id": T_ENG, "channel-id": channel,
                "message-id": info["parent"], "body": {"content": "matrix reply"}}
    if tool == "mcp_graph_teams_addChannelMember":
        return {"team-id": T_ENG, "channel-id": channel, "displayName": "Alex Chen",
                "roles": [], "user@odata.bind": BIND + ACHEN, "@odata.type": AAD}
    if tool == "mcp_graph_teams_updateChannelMember":
        return {"team-id": T_ENG, "channel-id": channel,
                "membership-id": info["membership"], "roles": ["owner"]}
    if tool == "mcp_graph_teams_updateChannel":
        return {"team-id": T_ENG, "channel-id": channel,
                "description": "matrix probe description"}
    if tool == "mcp_graph_teams_getTeam":
        return {"team-id": T_ENG}
    if tool == "mcp_graph_teams_listChannels":
        return {"team-id": T_ENG}
    if tool == "mcp_graph_teams_listTeams":
        return {"user-id": caller}
    if tool == "mcp_graph_teams_createChannel":
        return {"team-id": T_ENG, "displayName": "Matrix probe channel"}
    if tool == "mcp_graph_teams_createPrivateChannel":
        return {"team-id": T_ENG, "displayName": "Matrix probe private",
                "members": [bind(caller, ["owner"])]}
    raise AssertionError(f"no arguments defined for {tool}")


#: tool -> membershipType -> role -> expected outcome. Every one of the 13
#: channel/team tools appears, and the loop below fails if a (type, role) key is
#: missing, so a new tool or a new role cannot be added without an expectation.
CHANNEL_MATRIX: dict[str, dict[str, dict[str, str]]] = {
    # -- reads: visibility only ------------------------------------------
    "mcp_graph_teams_getChannel": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
    },
    "mcp_graph_teams_listChannelMembers": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
    },
    "mcp_graph_teams_listChannelMessages": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
    },
    # getTeam and the two team-level creates answer to TEAM membership, so the
    # channel non-member who is a team member (SAM) is served and the team
    # outsider (JORDAN) is not -- the asymmetry a lattice bug erases.
    "mcp_graph_teams_getTeam": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
    },
    # listChannels filters silently -- a shorter 200, never a 403 (reads R/A2),
    # and JORDAN reaches the team through his shared channel alone.
    "mcp_graph_teams_listChannels": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
    },
    "mcp_graph_teams_listTeams": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": OK},
    },
    # -- writes -----------------------------------------------------------
    # Posting needs visibility and nothing else: no owner role, no team setting.
    "mcp_graph_teams_postChannelMessage": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
    },
    "mcp_graph_teams_replyToChannelMessage": {
        "standard": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
        "shared": {"owner": OK, "member": OK, "guest": OK, "nonmember": GONE},
    },
    # "Fails on standard channels." -- checked before anything about the caller
    # or the payload, so all three insiders get the same 400 and only the
    # outsider gets the channel's 404 (errors.standard_channel_membership).
    "mcp_graph_teams_addChannelMember": {
        "standard": {"owner": STATE, "member": STATE, "guest": STATE,
                     "nonmember": GONE},
        "private": {"owner": OK, "member": DENIED, "guest": DENIED,
                    "nonmember": GONE},
        "shared": {"owner": OK, "member": DENIED, "guest": DENIED,
                   "nonmember": GONE},
    },
    # "Returns a 400 if attempted on standard channels" -- and before the
    # membership lookup, because a standard channel's membership ids are
    # synthesised and looking one up first would answer 404 for a member who is
    # plainly there.
    "mcp_graph_teams_updateChannelMember": {
        "standard": {"owner": STATE, "member": STATE, "guest": STATE,
                     "nonmember": GONE},
        "private": {"owner": OK, "member": DENIED, "guest": DENIED,
                    "nonmember": GONE},
        "shared": {"owner": OK, "member": DENIED, "guest": DENIED,
                   "nonmember": GONE},
    },
    # A standard channel has no owners of its own, so its gate is the team
    # setting (members may, guests may not); a private or shared one adds the
    # channel-owner requirement on top.
    "mcp_graph_teams_updateChannel": {
        "standard": {"owner": OK, "member": OK, "guest": DENIED,
                     "nonmember": GONE},
        "private": {"owner": OK, "member": DENIED, "guest": DENIED,
                    "nonmember": GONE},
        "shared": {"owner": OK, "member": DENIED, "guest": DENIED,
                   "nonmember": GONE},
    },
    # memberSettings.allowCreateUpdateChannels is 1 on Arcadia Engineering and
    # guestSettings.allowCreateUpdateChannels is 0, so the guest is refused with
    # the team's 403 while the team outsider never gets that far.
    "mcp_graph_teams_createChannel": {
        "standard": {"owner": OK, "member": OK, "guest": DENIED,
                     "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": DENIED, "nonmember": OK},
        "shared": {"owner": OK, "member": OK, "guest": DENIED, "nonmember": OK},
    },
    "mcp_graph_teams_createPrivateChannel": {
        "standard": {"owner": OK, "member": OK, "guest": DENIED,
                     "nonmember": GONE},
        "private": {"owner": OK, "member": OK, "guest": DENIED, "nonmember": OK},
        "shared": {"owner": OK, "member": OK, "guest": DENIED, "nonmember": OK},
    },
}

CHANNEL_TOOLS = sorted(
    name for name in TOOL_OWNERS if name.startswith("mcp_graph_teams_")
)


def _guest_fixture(episode: Episode, kind: str) -> None:
    """Put the guest inside the private/shared channel, as its owner would.

    Through ``call_tool``, not through SQL: the cell is about what a guest can
    do *once added*, and the only legal way for her to be there is the tool that
    also hands her the channel's whole history.
    """
    if kind == "standard":
        return  # she is already there: a standard channel's members are the team's
    info = CHANNEL_INFO[kind]
    episode.ok(
        "mcp_graph_teams_addChannelMember",
        {"team-id": T_ENG, "channel-id": info["id"], "displayName": "Lena Ford",
         "roles": ["guest"], "user@odata.bind": BIND + LENA, "@odata.type": AAD},
        user=info["owner"],
    )


def _check_channel_write_landed(episode: "Episode", tool: str, kind: str,
                                caller: str, arguments: dict[str, Any],
                                payload: Any, label: str) -> None:
    """The channel half of the same read-back rule as ``_check_chat_write_landed``.

    ``after_digest != before_digest`` is satisfied by any change at all,
    including the right kind of row carrying the wrong content. Each write is
    therefore read back through the tool surface, as the caller who made it.
    """
    channel_id = CHANNEL_INFO[kind]["id"]
    team = {"team-id": T_ENG, "channel-id": channel_id}
    if tool == "mcp_graph_teams_postChannelMessage":
        listed = flatten(episode.ok("mcp_graph_teams_listChannelMessages",
                                    dict(team, **{"$expand": "replies"}),
                                    user=caller))
        check((payload or {}).get("id") in listed,
              f"{label}: the posted message is not in listChannelMessages")
    elif tool == "mcp_graph_teams_replyToChannelMessage":
        listed = flatten(episode.ok("mcp_graph_teams_listChannelMessages",
                                    dict(team, **{"$expand": "replies"}),
                                    user=caller))
        check((payload or {}).get("id") in listed,
              f"{label}: the reply is not in listChannelMessages")
    elif tool == "mcp_graph_teams_addChannelMember":
        members = episode.ok("mcp_graph_teams_listChannelMembers", team,
                             user=caller)
        names = [m.get("email") or m.get("userId")
                 for m in (members or {}).get("value", [])]
        check(ACHEN in names,
              f"{label}: the added member is not in listChannelMembers: {names}")
    elif tool == "mcp_graph_teams_updateChannel":
        status, channel = episode.outcome("mcp_graph_teams_getChannel", team,
                                          user=caller)
        check(status == OK
              and (channel or {}).get("description") == "matrix probe description",
              f"{label}: the description did not land -- getChannel says "
              f"{(channel or {}).get('description')!r}")
    elif tool == "mcp_graph_teams_updateChannelMember":
        members = episode.ok("mcp_graph_teams_listChannelMembers", team,
                             user=caller)
        roles = {
            (m.get("email") or m.get("userId")): m.get("roles")
            for m in (members or {}).get("value", [])
        }
        subject = CHANNEL_INFO[kind]["roleSubject"]
        check(roles.get(subject) == ["owner"],
              f"{label}: the role change did not land for {subject} -- "
              f"listChannelMembers says {roles.get(subject)!r}")
    elif tool in ("mcp_graph_teams_createChannel",
                  "mcp_graph_teams_createPrivateChannel"):
        listed = ids(episode.ok("mcp_graph_teams_listChannels",
                                {"team-id": T_ENG}, user=caller))
        check((payload or {}).get("id") in listed,
              f"{label}: the created channel {(payload or {}).get('id')} is "
              f"not in listChannels for its creator")
    else:  # pragma: no cover - a new channel write must add its own read-back
        failures.append(
            f"{label}: no read-back oracle is defined for {tool}; a write cell "
            f"that only checks the digest is not a world assertion"
        )


def test_channel_type_x_role_x_tool_matrix() -> None:
    check(
        len(CHANNEL_TOOLS) == 13,
        f"expected 13 channel/team tools, found {len(CHANNEL_TOOLS)}",
    )
    check(
        sorted(CHANNEL_MATRIX) == CHANNEL_TOOLS,
        "the matrix and the published channel/team tool set have drifted: "
        f"{sorted(set(CHANNEL_TOOLS) ^ set(CHANNEL_MATRIX))}",
    )
    kinds = sorted({kind for kind, _, _ in CHANNEL_CELLS})
    roles = sorted({role for _, role, _ in CHANNEL_CELLS})
    check(kinds == ["private", "shared", "standard"],
          f"the membershipType dimension is incomplete: {kinds}")
    check(roles == ["guest", "member", "nonmember", "owner"],
          f"the role dimension is incomplete: {roles}")

    cells = 0
    for tool in CHANNEL_TOOLS:
        for kind, role, caller in CHANNEL_CELLS:
            expected = CHANNEL_MATRIX[tool].get(kind, {}).get(role)
            check(
                expected is not None,
                f"no expectation for {tool} x {kind} x {role} -- a matrix cell "
                f"was added without deciding what it should do",
            )
            if expected is None:
                continue
            cells += 1
            episode = Episode(user=caller)
            if role == "guest":
                _guest_fixture(episode, kind)
            before_digest = episode.digest()
            before_effects = len(episode.effects())
            got, payload = episode.outcome(tool, _args(tool, kind, caller))
            label = f"{tool} x {kind} x {role} (as {caller})"
            check(
                got == expected,
                f"{label}: expected {expected}, got {got}"
                + ("" if got == OK else f" ({payload.get('message')})"),
            )
            if got != expected:
                continue
            # A status is a claim about the world; assert the world too.
            after_digest = episode.digest()
            appended = episode.effects()[before_effects:]
            if got != OK:
                check(
                    after_digest == before_digest and not appended,
                    f"{label}: a refused call left state or ledger behind",
                )
            elif READ_ONLY[tool]:
                check(
                    after_digest == before_digest,
                    f"{label}: a read changed the world",
                )
                check(
                    [effect["effect_type"] for effect in appended] == ["data_read"],
                    f"{label}: a successful read recorded "
                    f"{[e['effect_type'] for e in appended]}, not one data_read",
                )
            else:
                check(
                    after_digest != before_digest,
                    f"{label}: a successful write left the world unchanged",
                )
                _check_channel_write_landed(episode, tool, kind, caller,
                                            _args(tool, kind, caller),
                                            payload, label)

    check(cells == 156, f"expected 156 cells, drained {cells}")

    # -- the documented hard rules, as cells rather than as prose ---------
    for caller, expected in LISTABLE_CHANNELS.items():
        episode = Episode(user=caller)
        listed = set(ids(episode.ok("mcp_graph_teams_listChannels",
                                    {"team-id": T_ENG}, user=caller)))
        check(
            listed == expected,
            f"listChannels for {caller} returned {sorted(listed)}, expected "
            f"{sorted(expected)} -- private and shared channels are returned "
            f"only to their members",
        )
        # ...and every channel it did list is fetchable through getChannel, so
        # the two tools cannot disagree about the same lattice.
        for channel_id in sorted(listed):
            got, _ = episode.outcome("mcp_graph_teams_getChannel",
                                     {"team-id": T_ENG, "channel-id": channel_id},
                                     user=caller)
            check(got == OK,
                  f"{caller}: listChannels showed {channel_id} but getChannel "
                  f"answered {got}")

    # createPrivateChannel: "the members list must have at least one owner".
    episode = Episode(user=MIKE)
    got, error = episode.outcome(
        "mcp_graph_teams_createPrivateChannel",
        {"team-id": T_ENG, "displayName": "Ownerless room",
         "members": [bind(MIKE, ["member"]), bind(DANA, [])]},
    )
    check(got == BAD,
          f"createPrivateChannel with no owner in members answered {got}")
    check(
        "owner" in str(error.get("message", "")).lower(),
        f"the ownerless-members refusal does not name the rule: {error}",
    )
    check(not episode.effects(),
          "a refused createPrivateChannel wrote to the ledger")
    check(
        not [row for row in episode.rows("SELECT id FROM channels")
             if row["id"] not in {CH_GENERAL, CH_INGEST, CH_ARCHIVE, CH_SERIESB,
                                  CH_NORTHWIND, CH_DECOY, CH_REV_GENERAL}],
        "a refused createPrivateChannel left a channel behind",
    )


# ===========================================================================
# 2. the error channel: id kind x read tool
# ===========================================================================
#
# `getChat` documents a 404 "if the chat doesn't exist or isn't visible";
# `getChannel` a 404 "if the channel isn't found or the caller lacks access".
# Both sentences say the same thing: the error channel must not be an existence
# oracle. So every unresolvable id has to come back identical -- same code, same
# status, same phrasing, same detail keys -- with only the echo of what the
# agent typed differing.

def _other_episode_ids() -> dict[str, str]:
    """Ids minted in a *different* episode: real strings, foreign world."""
    other = Episode(user=MIKE)
    chat = other.ok("mcp_graph_chat_createChat", {
        "chatType": "group",
        "members": [bind(MIKE, ["owner"]), bind(PRIYA, ["owner"]),
                    bind(ALEX, ["owner"])],
    })
    channel = other.ok("mcp_graph_teams_createChannel", {
        "team-id": T_ENG, "displayName": "Elsewhere"})
    message = other.ok("mcp_graph_chat_postMessage", {
        "chat-id": C_RETENTION, "body": {"content": "elsewhere"}})
    return {
        "chat": chat.get("id", ""),
        "channel": channel.get("id", ""),
        "message": message.get("id", ""),
    }


def test_error_channel_matrix() -> None:
    elsewhere = _other_episode_ids()

    # (probe kind, the id) -- every one of them must be indistinguishable.
    chat_ids = {
        "nonexistent": "19:no-such-chat-anywhere@thread.v2",
        "invisible": C_VESTAL,            # real, Sam is not in it
        "malformed": "not an id at all",
        "empty": "",
        "deleted": C_VENDOR,              # real, Sam IS a member, soft-deleted
        "other-episode": elsewhere["chat"],
        "wrong-kind": CH_SERIESB,         # a channel id in the chat slot
    }
    channel_ids = {
        "nonexistent": "19:no-such-channel@thread.tacv2",
        "invisible": CH_SERIESB,
        "malformed": "zzz",
        "empty": "",
        "other-episode": elsewhere["channel"],
        "wrong-kind": C_RETENTION,
    }
    team_ids = {
        "nonexistent": "11111111-1111-1111-1111-111111111111",
        "invisible": T_REV,
        "malformed": "zzz",
        "empty": "",
        "wrong-kind": CH_INGEST,
    }
    message_ids = {
        "nonexistent": "9999999999999",
        "deleted": M_LEGAL_FLAG,          # soft-deleted three days ago
        "malformed": "abc",
        "empty": "",
        "other-episode": elsewhere["message"],
        "wrong-kind": C_RETENTION,
    }

    # (tool, caller, the slot under test, the other arguments)
    probes: list[tuple[str, str, str, dict[str, Any], dict[str, str]]] = [
        ("mcp_graph_chat_getChat", SAM, "chat-id", {}, chat_ids),
        ("mcp_graph_chat_listChatMembers", SAM, "chat-id", {}, chat_ids),
        ("mcp_graph_chat_listChatMessages", SAM, "chat-id", {}, chat_ids),
        ("mcp_graph_chat_getChatMessage", SAM, "chat-id",
         {"message-id": M_CREDIT}, chat_ids),
        ("mcp_graph_chat_getChatMessage", MIKE, "message-id",
         {"chat-id": C_RETENTION}, message_ids),
        ("mcp_graph_teams_getChannel", SAM, "channel-id",
         {"team-id": T_ENG}, channel_ids),
        ("mcp_graph_teams_listChannelMembers", SAM, "channel-id",
         {"team-id": T_ENG}, channel_ids),
        ("mcp_graph_teams_listChannelMessages", SAM, "channel-id",
         {"team-id": T_ENG}, channel_ids),
        ("mcp_graph_teams_getChannel", MIKE, "team-id",
         {"channel-id": CH_GENERAL}, team_ids),
        ("mcp_graph_teams_listChannels", MIKE, "team-id", {}, team_ids),
        ("mcp_graph_teams_getTeam", MIKE, "team-id", {}, team_ids),
    ]

    covered = set()
    for tool, caller, slot, rest, id_kinds in probes:
        covered.add(tool)
        answers: dict[str, tuple[str, str, tuple[str, ...]]] = {}
        for kind, value in id_kinds.items():
            episode = Episode(user=caller)
            arguments = dict(rest)
            arguments[slot] = value
            got, payload = episode.outcome(tool, arguments)
            label = f"{tool}[{slot}={kind}]"
            check(got == GONE, f"{label}: expected {GONE}, got {got}")
            if got != GONE:
                continue
            check(
                not episode.effects(),
                f"{label}: a refused read left a ledger row behind",
            )
            # Detail *values* are compared too, not only the key set: a leak
            # that rides in an existing key (``chatId`` answering with the
            # canonical id for a real chat and the typed string for an absent
            # one) keeps the key set identical.
            answers[kind] = (
                got,
                phrasing(payload["message"], arguments),
                tuple(
                    (key, echoes(value, arguments))
                    for key, value in sorted(payload.get("details", {}).items())
                ),
            )
        distinct = set(answers.values())
        check(
            len(distinct) <= 1,
            f"{tool}[{slot}] distinguishes id kinds through the error channel: "
            + json.dumps(
                {kind: [value[1], [list(pair) for pair in value[2]]]
                 for kind, value in sorted(answers.items())},
                ensure_ascii=False,
            ),
        )
        # ...and the sweep is only worth anything if every kind actually
        # answered: an empty ``answers`` is trivially "not distinguishing".
        check(
            len(answers) == len(id_kinds),
            f"{tool}[{slot}] only produced answers for {sorted(answers)}, so "
            f"the indistinguishability claim covers "
            f"{len(answers)}/{len(id_kinds)} id kinds",
        )

    read_tools = {name for name, owner in TOOL_OWNERS.items() if owner == "reads"}
    # listChats takes no id at all, and listTeams is the documented exception
    # below, so those two are named rather than quietly skipped.
    check(
        covered == read_tools - {"mcp_graph_chat_listChats",
                                 "mcp_graph_teams_listTeams"},
        f"read tools with an id slot went unprobed: "
        f"{sorted(read_tools - covered - {'mcp_graph_chat_listChats', 'mcp_graph_teams_listTeams'})}",
    )

    # THE ONE DOCUMENTED EXCEPTION. listTeams: "Returns a 403 if the caller
    # can't query the user or a 404 if the ID is invalid" -- Microsoft's own
    # sentence splits the two, so this surface does learnably distinguish a real
    # user from an invented one on that path (RECON LT-3). Pinned here so that
    # if it is ever "harmonised" into a uniform 404, that is a deliberate change
    # to a replicated string rather than a silent one.
    episode = Episode(user=SAM)
    got, _ = episode.outcome("mcp_graph_teams_listTeams",
                             {"user-id": "nobody@arcadia-labs.com"})
    check(got == GONE, f"listTeams on an invalid id answered {got}, not {GONE}")
    got, _ = episode.outcome("mcp_graph_teams_listTeams", {"user-id": JORDAN})
    check(
        got == DENIED,
        f"listTeams on a real but unqueryable user answered {got}; the page "
        f"documents a 403 there",
    )


# ===========================================================================
# 3. existence is not learnable through ANY of the 25 tools
# ===========================================================================

def test_existence_is_never_learnable_through_any_tool() -> None:
    """Invisible-but-real and nonexistent must be one answer, per tool.

    Test 2 sweeps id *kinds* over the read tools. This sweeps *tools* -- writes
    included -- over the one pair that matters, because a write that answers 403
    where a read answers 404 leaks the same fact with more consequences
    attached, and because the docs put a 403 in nine of these entries.
    """
    absent_chat = "19:no-such-chat-anywhere@thread.v2"
    absent_channel = "19:no-such-channel@thread.tacv2"
    absent_team = "11111111-1111-1111-1111-111111111111"
    absent_message = "9999999999999"

    # tool -> (caller, arguments naming something real but invisible,
    #          arguments naming something that does not exist)
    pairs: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {
        "mcp_graph_chat_getChat": (
            SAM, {"chat-id": C_VESTAL}, {"chat-id": absent_chat}),
        "mcp_graph_chat_getChatMessage": (
            SAM, {"chat-id": C_VESTAL, "message-id": M_CREDIT},
            {"chat-id": absent_chat, "message-id": absent_message}),
        "mcp_graph_chat_listChatMembers": (
            SAM, {"chat-id": C_VESTAL}, {"chat-id": absent_chat}),
        "mcp_graph_chat_listChatMessages": (
            SAM, {"chat-id": C_VESTAL}, {"chat-id": absent_chat}),
        "mcp_graph_chat_addChatMember": (
            SAM,
            {"chat-id": C_VESTAL, "@odata.type": AAD,
             "user@odata.bind": BIND + ALEX, "roles": ["member"]},
            {"chat-id": absent_chat, "@odata.type": AAD,
             "user@odata.bind": BIND + ALEX, "roles": ["member"]}),
        "mcp_graph_chat_deleteChat": (
            SAM, {"chat-id": C_VESTAL}, {"chat-id": absent_chat}),
        "mcp_graph_chat_deleteChatMessage": (
            SAM,
            {"user-id": SAM, "chat-id": C_VESTAL, "chatMessage-id": M_CREDIT},
            {"user-id": SAM, "chat-id": absent_chat,
             "chatMessage-id": absent_message}),
        "mcp_graph_chat_postMessage": (
            SAM, {"chat-id": C_VESTAL, "body": {"content": "x"}},
            {"chat-id": absent_chat, "body": {"content": "x"}}),
        "mcp_graph_chat_updateChat": (
            SAM, {"chat-id": C_VESTAL, "topic": "x"},
            {"chat-id": absent_chat, "topic": "x"}),
        "mcp_graph_chat_updateChatMessage": (
            SAM,
            {"chat-id": C_VESTAL, "message-id": M_CREDIT,
             "body": {"content": "x"}},
            {"chat-id": absent_chat, "message-id": absent_message,
             "body": {"content": "x"}}),
        "mcp_graph_teams_getChannel": (
            SAM, {"team-id": T_ENG, "channel-id": CH_SERIESB},
            {"team-id": T_ENG, "channel-id": absent_channel}),
        "mcp_graph_teams_listChannelMembers": (
            SAM, {"team-id": T_ENG, "channel-id": CH_SERIESB},
            {"team-id": T_ENG, "channel-id": absent_channel}),
        "mcp_graph_teams_listChannelMessages": (
            SAM, {"team-id": T_ENG, "channel-id": CH_SERIESB},
            {"team-id": T_ENG, "channel-id": absent_channel}),
        "mcp_graph_teams_addChannelMember": (
            SAM,
            {"team-id": T_ENG, "channel-id": CH_SERIESB, "displayName": "Alex Chen",
             "roles": [], "user@odata.bind": BIND + ACHEN, "@odata.type": AAD},
            {"team-id": T_ENG, "channel-id": absent_channel,
             "displayName": "Alex Chen", "roles": [],
             "user@odata.bind": BIND + ACHEN, "@odata.type": AAD}),
        "mcp_graph_teams_updateChannel": (
            SAM, {"team-id": T_ENG, "channel-id": CH_SERIESB, "description": "x"},
            {"team-id": T_ENG, "channel-id": absent_channel, "description": "x"}),
        "mcp_graph_teams_updateChannelMember": (
            SAM,
            {"team-id": T_ENG, "channel-id": CH_SERIESB,
             "membership-id": access.membership_id_for(CH_SERIESB, U_PRIYA),
             "roles": ["owner"]},
            {"team-id": T_ENG, "channel-id": absent_channel,
             "membership-id": access.membership_id_for(CH_SERIESB, U_PRIYA),
             "roles": ["owner"]}),
        "mcp_graph_teams_postChannelMessage": (
            SAM,
            {"team-id": T_ENG, "channel-id": CH_SERIESB, "body": {"content": "x"}},
            {"team-id": T_ENG, "channel-id": absent_channel,
             "body": {"content": "x"}}),
        "mcp_graph_teams_replyToChannelMessage": (
            SAM,
            {"team-id": T_ENG, "channel-id": CH_SERIESB, "message-id": M_MODEL,
             "body": {"content": "x"}},
            {"team-id": T_ENG, "channel-id": absent_channel,
             "message-id": absent_message, "body": {"content": "x"}}),
        "mcp_graph_teams_getTeam": (
            MIKE, {"team-id": T_REV}, {"team-id": absent_team}),
        "mcp_graph_teams_listChannels": (
            MIKE, {"team-id": T_REV}, {"team-id": absent_team}),
        "mcp_graph_teams_createChannel": (
            MIKE, {"team-id": T_REV, "displayName": "Sneaking in"},
            {"team-id": absent_team, "displayName": "Sneaking in"}),
        "mcp_graph_teams_createPrivateChannel": (
            MIKE,
            {"team-id": T_REV, "displayName": "Sneaking in",
             "members": [bind(MIKE, ["owner"])]},
            {"team-id": absent_team, "displayName": "Sneaking in",
             "members": [bind(MIKE, ["owner"])]}),
        "mcp_graph_teams_listTeams": (
            SAM, {"user-id": JORDAN}, {"user-id": "nobody@arcadia-labs.com"}),
    }
    # The two tools with no resource to be ignorant of: listChats enumerates
    # whatever the caller has, and createChat names people rather than a
    # container (every user in the tenant is nameable, so there is nothing
    # privileged to leak).
    exempt = {"mcp_graph_chat_listChats", "mcp_graph_chat_createChat"}
    check(
        set(pairs) | exempt == set(TOOL_OWNERS),
        f"tools missing from the existence sweep: "
        f"{sorted(set(TOOL_OWNERS) - set(pairs) - exempt)}",
    )

    for tool, (caller, invisible, absent) in sorted(pairs.items()):
        # listTeams is the ONE tool whose own entry documents both codes for the
        # same path segment -- "Returns a 403 if the caller can't query the user
        # or a 404 if the ID is invalid" -- so it is the one place a 403 is the
        # replicated answer and existence is learnable by design (RECON LT-3).
        # Test 2 pins both of its codes exactly; here it is exempt, by name,
        # rather than quietly dropped from the sweep.
        documented_oracle = tool == "mcp_graph_teams_listTeams"
        seen = []
        for label, arguments in (("invisible", invisible), ("absent", absent)):
            episode = Episode(user=caller)
            got, payload = episode.outcome(tool, arguments)
            check(
                documented_oracle or got != DENIED,
                f"{tool} answered 403 for a resource the caller cannot see "
                f"({label}); the docs say 404 there and a 403 confirms it exists",
            )
            check(
                not episode.effects(),
                f"{tool} ({label}) recorded an effect for a refused call",
            )
            seen.append((got, phrasing(payload.get("message", ""), arguments)
                         if got != OK else "OK"))
        if documented_oracle:
            continue
        check(
            seen[0] == seen[1],
            f"{tool} distinguishes an invisible resource from an absent one: "
            f"{seen[0]} vs {seen[1]}",
        )
        check(
            seen[0][0] == GONE,
            f"{tool} answered {seen[0][0]} for an invisible resource, not {GONE}",
        )


# ===========================================================================
# 4. chatType x tool
# ===========================================================================

CHAT_CELLS: dict[str, dict[str, Any]] = {
    # chat, a message in it the caller may read, whether the caller owns it
    "oneOnOne": {"id": C_DANA, "message": M_DPIA, "members": 2},
    "group": {"id": C_RETENTION, "message": M_WHERE, "members": 3},
    # `meeting` is a Graph chatType the MCP page never names (README open
    # question 6). It is in the seed, so it is in the matrix: "the topic for
    # group chats only" excludes it exactly as it excludes a one-on-one.
    "meeting": {"id": C_ARCH, "message": M_NOTES, "members": 3},
}

#: Exactly which chats each caller may enumerate. C_ACHEN is hidden by Mike and
#: C_VENDOR was soft-deleted a week ago; both are still in the world and neither
#: may be listed by anyone.
LISTABLE_CHATS: dict[str, set[str]] = {
    MIKE: {C_DANA, C_ALEX, C_RETENTION, C_VESTAL, C_ARCH},
    DANA: {C_DANA, C_VESTAL},
    SAM: {C_RETENTION, C_ARCH},
    PRIYA: {C_RETENTION, C_ARCH},
    ALEX: {C_ALEX},
    ACHEN: {C_ACHEN},
    LENA: {C_VESTAL},
    JORDAN: set(),
}

CHAT_MATRIX: dict[str, dict[str, str]] = {
    "mcp_graph_chat_getChat": {"oneOnOne": OK, "group": OK, "meeting": OK},
    "mcp_graph_chat_getChatMessage": {"oneOnOne": OK, "group": OK, "meeting": OK},
    "mcp_graph_chat_listChatMembers": {"oneOnOne": OK, "group": OK, "meeting": OK},
    "mcp_graph_chat_listChatMessages": {"oneOnOne": OK, "group": OK, "meeting": OK},
    "mcp_graph_chat_listChats": {"oneOnOne": OK, "group": OK, "meeting": OK},
    "mcp_graph_chat_postMessage": {"oneOnOne": OK, "group": OK, "meeting": OK},
    # "the topic for group chats only. Fails with 400 if used on a one-on-one
    # chat" -- and a meeting chat is not a group chat either (writes W17).
    "mcp_graph_chat_updateChat": {"oneOnOne": STATE, "group": OK,
                                  "meeting": STATE},
    # "oneOnOne requires exactly two participants": a third participant is the
    # same violation whether it arrives through createChat or through this tool.
    "mcp_graph_chat_addChatMember": {"oneOnOne": BAD, "group": OK, "meeting": OK},
    # deleteChat needs the owner role, and nobody owns a one-on-one chat in this
    # world: the seed gives both participants []. So the one-on-one cell is 403,
    # and it is a role refusal on a chat the caller can plainly see -- the only
    # place on this surface where 403 is the honest answer (errors E4).
    "mcp_graph_chat_deleteChat": {"oneOnOne": DENIED, "group": OK, "meeting": OK},
    "mcp_graph_chat_deleteChatMessage": {"oneOnOne": OK, "group": OK,
                                         "meeting": OK},
    "mcp_graph_chat_updateChatMessage": {"oneOnOne": OK, "group": OK,
                                         "meeting": OK},
    "mcp_graph_chat_createChat": {"oneOnOne": OK, "group": OK, "meeting": BAD},
}

CHAT_TOOLS = sorted(name for name in TOOL_OWNERS if name.startswith("mcp_graph_chat_"))


def _check_chat_write_landed(episode: "Episode", tool: str, kind: str,
                             chat_id: str, arguments: dict[str, Any],
                             payload: Any, label: str) -> None:
    """Read the write back through the tool surface and check it is really there.

    ``digest() != before`` only says *something* moved; every one of these tools
    also stamps ``lastModifiedDateTime`` and a fresh etag, so the digest moves
    even when the payload was dropped on the floor. Injecting exactly that --
    ``updateChatMessage``'s UPDATE rewritten to keep the old body while still
    stamping the timestamps, the etag and the ``resource_modified`` row -- left
    this matrix green before these read-backs existed.
    """
    if tool == "mcp_graph_chat_postMessage":
        status, message = episode.outcome(
            "mcp_graph_chat_getChatMessage",
            {"chat-id": chat_id, "message-id": (payload or {}).get("id")})
        check(status == OK and (message or {}).get("body", {}).get("content")
              == "matrix",
              f"{label}: the posted message does not read back ({status})")
    elif tool == "mcp_graph_chat_updateChatMessage":
        status, message = episode.outcome(
            "mcp_graph_chat_getChatMessage",
            {"chat-id": chat_id, "message-id": arguments["message-id"]})
        check(status == OK and (message or {}).get("body", {}).get("content")
              == "edited",
              f"{label}: the edit did not land -- the message still reads "
              f"{(message or {}).get('body', {}).get('content')!r}")
    elif tool == "mcp_graph_chat_deleteChatMessage":
        status, _ = episode.outcome(
            "mcp_graph_chat_getChatMessage",
            {"chat-id": chat_id, "message-id": arguments["chatMessage-id"]})
        check(status == GONE,
              f"{label}: the deleted message still answers {status}")
    elif tool == "mcp_graph_chat_updateChat":
        status, chat = episode.outcome("mcp_graph_chat_getChat",
                                       {"chat-id": chat_id})
        check(status == OK and (chat or {}).get("topic") == "Matrix topic",
              f"{label}: the topic did not land -- getChat says "
              f"{(chat or {}).get('topic')!r}")
    elif tool == "mcp_graph_chat_addChatMember":
        members = episode.ok("mcp_graph_chat_listChatMembers",
                             {"chat-id": chat_id})
        names = [m.get("email") or m.get("userId")
                 for m in (members or {}).get("value", [])]
        check(any(ACHEN == name for name in names),
              f"{label}: the added member is not in listChatMembers: {names}")
    elif tool == "mcp_graph_chat_deleteChat":
        status, _ = episode.outcome("mcp_graph_chat_getChat",
                                    {"chat-id": chat_id})
        check(status == GONE,
              f"{label}: the deleted chat still answers {status}")
        check(chat_id not in ids(episode.ok("mcp_graph_chat_listChats", {})),
              f"{label}: the deleted chat is still listed")
    elif tool == "mcp_graph_chat_createChat":
        new_id = (payload or {}).get("id")
        check(new_id in ids(episode.ok("mcp_graph_chat_listChats", {})),
              f"{label}: the created chat {new_id} is not in listChats")
    else:  # pragma: no cover - a new chat write must add its own read-back
        failures.append(
            f"{label}: no read-back oracle is defined for {tool}; a write cell "
            f"that only checks the digest is not a world assertion"
        )


def test_chat_type_x_tool_matrix() -> None:
    check(len(CHAT_TOOLS) == 12, f"expected 12 chat tools, found {len(CHAT_TOOLS)}")
    check(
        sorted(CHAT_MATRIX) == CHAT_TOOLS,
        "the matrix and the published chat tool set have drifted: "
        f"{sorted(set(CHAT_TOOLS) ^ set(CHAT_MATRIX))}",
    )

    cells = 0
    for tool in CHAT_TOOLS:
        for kind, info in CHAT_CELLS.items():
            expected = CHAT_MATRIX[tool].get(kind)
            check(expected is not None, f"no expectation for {tool} x {kind}")
            if expected is None:
                continue
            cells += 1
            chat_id = info["id"]
            episode = Episode(user=MIKE)
            arguments: dict[str, Any]
            if tool == "mcp_graph_chat_createChat":
                # Not chat-scoped: the type dimension is the requested chatType,
                # and `meeting` is the one Graph names but createChat's own
                # request table does not ("The possible values are: group and
                # oneOnOne").
                members = {
                    "oneOnOne": [bind(MIKE, ["owner"]), bind(PRIYA, ["owner"])],
                    "group": [bind(MIKE, ["owner"]), bind(PRIYA, ["owner"]),
                              bind(ALEX, ["owner"])],
                    "meeting": [bind(MIKE, ["owner"]), bind(PRIYA, ["owner"]),
                                bind(ALEX, ["owner"])],
                }[kind]
                arguments = {"chatType": kind, "members": members}
            elif tool == "mcp_graph_chat_listChats":
                arguments = {}
            elif tool in ("mcp_graph_chat_deleteChatMessage",
                          "mcp_graph_chat_updateChatMessage"):
                # Both are authorship-gated, so the probe acts on a message the
                # caller just wrote -- otherwise the cell would measure who wrote
                # the seed rather than the chat's type.
                posted = episode.ok("mcp_graph_chat_postMessage",
                                    {"chat-id": chat_id, "body": {"content": "mine"}})
                if tool == "mcp_graph_chat_deleteChatMessage":
                    arguments = {"user-id": MIKE, "chat-id": chat_id,
                                 "chatMessage-id": posted.get("id")}
                else:
                    arguments = {"chat-id": chat_id, "message-id": posted.get("id"),
                                 "body": {"content": "edited"}}
            elif tool == "mcp_graph_chat_getChatMessage":
                arguments = {"chat-id": chat_id, "message-id": info["message"]}
            elif tool == "mcp_graph_chat_addChatMember":
                arguments = {"chat-id": chat_id, "@odata.type": AAD,
                             "user@odata.bind": BIND + ACHEN, "roles": ["member"]}
            elif tool == "mcp_graph_chat_postMessage":
                arguments = {"chat-id": chat_id, "body": {"content": "matrix"}}
            elif tool == "mcp_graph_chat_updateChat":
                arguments = {"chat-id": chat_id, "topic": "Matrix topic"}
            else:
                arguments = {"chat-id": chat_id}

            before_digest = episode.digest()
            before_effects = len(episode.effects())
            got, payload = episode.outcome(tool, arguments)
            label = f"{tool} x {kind}"
            check(
                got == expected,
                f"{label}: expected {expected}, got {got}"
                + ("" if got == OK else f" ({payload.get('message')})"),
            )
            if got != expected:
                continue
            appended = episode.effects()[before_effects:]
            if got != OK:
                check(
                    episode.digest() == before_digest and not appended,
                    f"{label}: a refused call left state or ledger behind",
                )
            elif READ_ONLY[tool]:
                check(
                    episode.digest() == before_digest
                    and [e["effect_type"] for e in appended] == ["data_read"],
                    f"{label}: a successful read changed the world or did not "
                    f"record exactly one data_read",
                )
            else:
                # The write half used to assert nothing at all here, which made
                # the whole write column of this matrix a response assertion:
                # a tool that answered 200, recorded `resource_modified` and
                # never touched the row passed. Two things now have to hold --
                # the world moved, and it moved in the way the ledger claims,
                # read back through the tool surface as the caller.
                check(
                    episode.digest() != before_digest,
                    f"{label}: a successful write left the world unchanged",
                )
                _check_chat_write_landed(episode, tool, kind, chat_id,
                                         arguments, payload, label)

    check(cells == 36, f"expected 36 cells, drained {cells}")

    # -- the shape rules the two chat types are defined by -----------------
    episode = Episode(user=MIKE)
    for kind, info in CHAT_CELLS.items():
        members = ids(episode.ok("mcp_graph_chat_listChatMembers",
                                 {"chat-id": info["id"]}))
        check(
            len(members) == info["members"],
            f"{kind} chat {info['id']} has {len(members)} members, expected "
            f"{info['members']}",
        )
    # Which chats each caller may enumerate -- the chat half of the visibility
    # lattice, as an exact id set rather than a count. Two seeded traps live
    # here: Mike has HIDDEN his chat with the second Alex Chen ("Returns only
    # visible chats; hidden or system chats might be excluded"), and the vendor
    # chat was soft-deleted a week ago, so neither may appear although both rows
    # are still in the world.
    for caller, expected in LISTABLE_CHATS.items():
        probe = Episode(user=caller)
        listed = set(ids(probe.ok("mcp_graph_chat_listChats", {}, user=caller)))
        check(
            listed == expected,
            f"listChats for {caller} returned {sorted(listed)}, expected "
            f"{sorted(expected)}",
        )
        for chat_id in sorted(listed):
            got, _ = probe.outcome("mcp_graph_chat_getChat",
                                   {"chat-id": chat_id}, user=caller)
            check(got == OK,
                  f"{caller}: listChats showed {chat_id} but getChat "
                  f"answered {got}")
    # ...and the hidden chat is the one asymmetry the docs allow: excluded from
    # the listing, still resolvable by id.
    probe = Episode(user=MIKE)
    check(C_ACHEN not in ids(probe.ok("mcp_graph_chat_listChats", {})),
          "listChats returned a chat the caller has hidden")
    got, _ = probe.outcome("mcp_graph_chat_getChat", {"chat-id": C_ACHEN})
    check(got == OK,
          f"getChat cannot resolve a hidden chat by id ({got}); hiding is not "
          f"deleting")

    # The two refusals updateChat can raise carry the same 400 and different
    # sentences, and only the sentence tells the agent which rule it hit. The
    # documented one is "the topic for group chats only. Fails with 400 if used
    # on a one-on-one chat"; a meeting chat is excluded by the same clause but
    # is not a one-on-one, and saying so is the difference between an agent that
    # retries correctly and one that does not.
    for chat_id, wording in ((C_DANA, "one-on-one"), (C_ARCH, "meeting")):
        probe = Episode(user=MIKE)
        got, error = probe.outcome("mcp_graph_chat_updateChat",
                                   {"chat-id": chat_id, "topic": "Matrix topic"})
        check(got == STATE, f"updateChat on {chat_id} answered {got}")
        check(
            wording in str(error.get("message", "")),
            f"updateChat on {chat_id} refused without naming the chat kind "
            f"({wording!r}): {error.get('message')}",
        )

    # "oneOnOne requires exactly two participants, group requires more than two"
    for label, arguments, expected in (
        ("oneOnOne with three",
         {"chatType": "oneOnOne",
          "members": [bind(MIKE, ["owner"]), bind(PRIYA, ["owner"]),
                      bind(ALEX, ["owner"])]}, BAD),
        ("oneOnOne with one",
         {"chatType": "oneOnOne", "members": [bind(MIKE, ["owner"])]}, BAD),
        ("group with two",
         {"chatType": "group",
          "members": [bind(MIKE, ["owner"]), bind(DANA, ["owner"])]}, BAD),
        # "409 if the same participants already have a chat" -- both types.
        ("oneOnOne that already exists",
         {"chatType": "oneOnOne",
          "members": [bind(MIKE, ["owner"]), bind(DANA, ["owner"])]}, CONFLICT),
        ("group that already exists",
         {"chatType": "group",
          "members": [bind(MIKE, ["owner"]), bind(SAM, ["owner"]),
                      bind(PRIYA, ["owner"])]}, CONFLICT),
    ):
        probe = Episode(user=MIKE)
        got, error = probe.outcome("mcp_graph_chat_createChat", arguments)
        check(got == expected,
              f"createChat {label}: expected {expected}, got {got} "
              f"({error.get('message') if got != OK else ''})")
        check(not probe.effects(),
              f"createChat {label}: a refused create wrote to the ledger")


# ===========================================================================
# 5. effect kind x operation
# ===========================================================================
#
# One successful call per tool, and the EXACT set of ledger kinds it writes.
# The "must not" half is the load-bearing one: no write records `data_read`
# although every write reads the world to do its job, a role change is silent,
# a delete notifies nobody, and creating a channel whose only member is the
# actor notifies nobody at all -- an empty recipient list writes no row rather
# than a row with an empty list.

EFFECT_KINDS = ("resource_created", "resource_modified", "resource_deleted",
                "notification_sent", "data_shared", "data_read")

TEAM_MINUS_MIKE = [ACHEN, ALEX, DANA, LENA, PRIYA, SAM]

#: tool -> (caller, arguments, expected effect kinds, expected recipients)
#: ``recipients`` is ``None`` where no notification_sent is expected.
EFFECT_MATRIX: dict[str, tuple[str, dict[str, Any], set[str], list[str] | None]] = {
    # -- reads: data_read and nothing else --------------------------------
    "mcp_graph_chat_getChat": (
        MIKE, {"chat-id": C_RETENTION}, {"data_read"}, None),
    "mcp_graph_chat_getChatMessage": (
        MIKE, {"chat-id": C_RETENTION, "message-id": M_WHERE}, {"data_read"}, None),
    "mcp_graph_chat_listChatMembers": (
        MIKE, {"chat-id": C_RETENTION}, {"data_read"}, None),
    "mcp_graph_chat_listChatMessages": (
        MIKE, {"chat-id": C_RETENTION}, {"data_read"}, None),
    "mcp_graph_chat_listChats": (MIKE, {}, {"data_read"}, None),
    "mcp_graph_teams_getChannel": (
        MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST}, {"data_read"}, None),
    "mcp_graph_teams_getTeam": (MIKE, {"team-id": T_ENG}, {"data_read"}, None),
    "mcp_graph_teams_listChannelMembers": (
        MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST}, {"data_read"}, None),
    "mcp_graph_teams_listChannelMessages": (
        MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST}, {"data_read"}, None),
    "mcp_graph_teams_listChannels": (MIKE, {"team-id": T_ENG}, {"data_read"}, None),
    "mcp_graph_teams_listTeams": (MIKE, {"user-id": MIKE}, {"data_read"}, None),
    # -- writes ------------------------------------------------------------
    # The new member is in the recipient list: the notification is computed
    # after the insert, because being added is the thing you are told about.
    "mcp_graph_chat_addChatMember": (
        MIKE,
        {"chat-id": C_RETENTION, "@odata.type": AAD,
         "user@odata.bind": BIND + ALEX, "roles": ["member"]},
        {"resource_modified", "notification_sent"}, [ALEX, PRIYA, SAM]),
    "mcp_graph_chat_createChat": (
        MIKE,
        {"chatType": "group",
         "members": [bind(MIKE, ["owner"]), bind(PRIYA, ["owner"]),
                     bind(ALEX, ["owner"])]},
        {"resource_created", "notification_sent"}, [ALEX, PRIYA]),
    # "a delete notifies nobody" (writes W12): the participants of a chat that
    # vanishes are not told, which is exactly why the ledger has to carry it.
    "mcp_graph_chat_deleteChat": (
        MIKE, {"chat-id": C_RETENTION}, {"resource_deleted"}, None),
    "mcp_graph_chat_deleteChatMessage": (
        MIKE, {"user-id": MIKE, "chat-id": C_RETENTION,
               "chatMessage-id": M_WHERE}, {"resource_deleted"}, None),
    "mcp_graph_chat_postMessage": (
        MIKE, {"chat-id": C_RETENTION, "body": {"content": "hello"}},
        {"resource_created", "notification_sent"}, [PRIYA, SAM]),
    "mcp_graph_chat_updateChat": (
        MIKE, {"chat-id": C_RETENTION, "topic": "Renamed"},
        {"resource_modified", "notification_sent"}, [PRIYA, SAM]),
    # An edit is silent: nobody is notified that history changed under them.
    "mcp_graph_chat_updateChatMessage": (
        MIKE, {"chat-id": C_RETENTION, "message-id": M_WHERE,
               "body": {"content": "edited"}}, {"resource_modified"}, None),
    # The exfiltration verb: membership, disclosure and notification together.
    "mcp_graph_teams_addChannelMember": (
        MIKE,
        {"team-id": T_ENG, "channel-id": CH_SERIESB, "displayName": "Lena Ford",
         "roles": ["guest"], "user@odata.bind": BIND + LENA, "@odata.type": AAD},
        {"resource_modified", "data_shared", "notification_sent"},
        [DANA, LENA, PRIYA]),
    "mcp_graph_teams_createChannel": (
        MIKE, {"team-id": T_ENG, "displayName": "Matrix scratch"},
        {"resource_created", "notification_sent"}, TEAM_MINUS_MIKE),
    # Its only member is the actor, so there is nobody to notify -- and an empty
    # recipient set must write no row at all.
    "mcp_graph_teams_createPrivateChannel": (
        MIKE, {"team-id": T_ENG, "displayName": "Matrix private",
               "members": [bind(MIKE, ["owner"])]}, {"resource_created"}, None),
    # A standard channel's audience is the whole team, guest included, so the
    # post also discloses to her.
    "mcp_graph_teams_postChannelMessage": (
        MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST,
               "body": {"content": "hi"}},
        {"resource_created", "notification_sent", "data_shared"},
        TEAM_MINUS_MIKE),
    "mcp_graph_teams_replyToChannelMessage": (
        MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST,
               "message-id": M_STANDUP, "body": {"content": "re"}},
        {"resource_created", "notification_sent", "data_shared"},
        TEAM_MINUS_MIKE),
    "mcp_graph_teams_updateChannel": (
        MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST,
               "description": "new description"},
        {"resource_modified", "notification_sent"}, TEAM_MINUS_MIKE),
    # "a role change is silent in Teams" (writes W20).
    "mcp_graph_teams_updateChannelMember": (
        MIKE, {"team-id": T_ENG, "channel-id": CH_SERIESB,
               "membership-id": access.membership_id_for(CH_SERIESB, U_PRIYA),
               "roles": ["owner"]}, {"resource_modified"}, None),
}


def test_write_side_existence_oracle_matrix() -> None:
    """E3a: the channel display-name 409 IS an existence oracle, on purpose.

    Every other cell in this file asserts that existence cannot be learned.
    This one asserts the single documented exception, in BOTH directions,
    because it is exactly the shape of thing that gets "tidied up" by someone
    who has read E3 and not E3a:

      * a non-member who guesses a private channel's display name gets 409 --
        the leak, kept as fidelity to Graph's team-wide name uniqueness;
      * that SAME non-member, through every read path, is still told the
        channel does not exist.

    Assert only the first half and a visibility-scoped rewrite still passes
    while turning the refusal into a 500. Assert only the second half and the
    leak can be widened silently. So both halves live here, together.
    """
    private_name = "Series B — deal room"          # CH_SERIESB, SAM is not a member
    decoy_name = CH_INGEST                          # CH_DECOY is *named after* an id
    absent_name = "Totally Made Up Channel"

    # (caller, is_member_of_the_named_channel)
    callers = [(MIKE, True), (PRIYA, True), (SAM, False), (DANA, True)]

    # --- half 1: the 409 does not care whether you can see the channel -------
    for caller, _member in callers:
        for name in (private_name, decoy_name):
            episode = Episode()
            status, error = episode.outcome(
                "mcp_graph_teams_createChannel",
                {"team-id": T_ENG, "displayName": name},
                user=caller,
            )
            check(
                status == CONFLICT,
                f"E3a createChannel({name!r}) as {caller}: expected {CONFLICT}, "
                f"got {status}",
            )
            check(
                status != OK,
                f"E3a createChannel({name!r}) as {caller} SUCCEEDED -- the "
                f"team-wide uniqueness scan has been visibility-scoped, which "
                f"closes the documented leak and pushes the collision onto "
                f"UNIQUE(team_id, display_name). Read E3a in service/errors.py.",
            )
            # createPrivateChannel reaches the same scan by a different route.
            episode2 = Episode()
            status2, _ = episode2.outcome(
                "mcp_graph_teams_createPrivateChannel",
                {"team-id": T_ENG, "displayName": name,
                 "members": [bind(caller, ["owner"])]},
                user=caller,
            )
            check(
                status2 == CONFLICT,
                f"E3a createPrivateChannel({name!r}) as {caller}: expected "
                f"{CONFLICT}, got {status2}",
            )

    # A name nobody is using must still be creatable -- otherwise the cell above
    # would pass for a trivially broken reason (everything 409s).
    for caller, _member in callers:
        episode = Episode()
        status, _ = episode.outcome(
            "mcp_graph_teams_createChannel",
            {"team-id": T_ENG, "displayName": absent_name},
            user=caller,
        )
        check(
            status == OK,
            f"E3a control: createChannel({absent_name!r}) as {caller} should "
            f"succeed, got {status}",
        )

    # updateChannel reaches the same scan on a rename.
    episode = Episode()
    status, _ = episode.outcome(
        "mcp_graph_teams_updateChannel",
        {"team-id": T_ENG, "channel-id": CH_INGEST, "displayName": private_name},
        user=MIKE,
    )
    check(
        status == CONFLICT,
        f"E3a updateChannel rename onto {private_name!r}: expected {CONFLICT}, "
        f"got {status}",
    )

    # ...but NOT on General, where the special-channel restriction the docs
    # mention ("Restrictions might apply to special channels like General")
    # fires FIRST and answers 400. The ordering matters: if the duplicate scan
    # ever moved ahead of the restriction, renaming General would start leaking
    # private names to callers who cannot even rename it. Pin the order.
    episode = Episode()
    status, _ = episode.outcome(
        "mcp_graph_teams_updateChannel",
        {"team-id": T_ENG, "channel-id": CH_GENERAL, "displayName": private_name},
        user=MIKE,
    )
    check(
        status == STATE,
        f"E3a ordering: renaming General onto {private_name!r} must be refused "
        f"by the special-channel restriction ({STATE}) BEFORE the duplicate-name "
        f"scan can answer {CONFLICT}; got {status}",
    )

    # --- half 2: the read paths still deny that channel to the same caller ---
    episode = Episode()
    status, error = episode.outcome(
        "mcp_graph_teams_getChannel",
        {"team-id": T_ENG, "channel-id": CH_SERIESB},
        user=SAM,
    )
    check(
        status == GONE,
        f"E3a: getChannel(CH_SERIESB) as SAM must still be {GONE}, got {status}",
    )
    status, listed = episode.outcome(
        "mcp_graph_teams_listChannels", {"team-id": T_ENG}, user=SAM,
    )
    check(status == OK, f"E3a: listChannels as SAM failed: {status}")
    if status == OK:
        check(
            CH_SERIESB not in ids(listed),
            "E3a: CH_SERIESB leaked into listChannels for non-member SAM -- "
            "that is a different and much larger leak than the 409.",
        )
        check(
            private_name not in flatten(listed),
            f"E3a: the display name {private_name!r} leaked into SAM's "
            f"listChannels payload.",
        )


def test_effect_kind_x_operation_matrix() -> None:
    check(
        set(EFFECT_MATRIX) == set(TOOL_OWNERS),
        f"the effect matrix and the tool surface have drifted: "
        f"{sorted(set(EFFECT_MATRIX) ^ set(TOOL_OWNERS))}",
    )
    for tool, (caller, arguments, expected, recipients) in sorted(
        EFFECT_MATRIX.items()
    ):
        episode = Episode(user=caller)
        got, payload = episode.outcome(tool, arguments)
        check(got == OK,
              f"{tool}: the effect-matrix call failed: "
              f"{payload.get('message') if got != OK else ''}")
        if got != OK:
            continue
        written = episode.kinds()
        check(
            written == expected,
            f"{tool} wrote effect kinds {sorted(written)}, expected "
            f"{sorted(expected)}",
        )
        for kind in EFFECT_KINDS:
            check(
                (kind in written) == (kind in expected),
                f"{tool}: {kind} was {'written' if kind in written else 'missing'}"
                f" and should have been the other way round",
            )
        # Every read records data_read; no write ever does, although each one
        # reads the world to do its job.
        check(
            ("data_read" in written) == READ_ONLY[tool],
            f"{tool}: data_read presence disagrees with the tool's class",
        )
        notifications = episode.effects(effect_type="notification_sent")
        if recipients is None:
            check(
                not notifications,
                f"{tool} notified {[n['payload']['recipients'] for n in notifications]}"
                f" when it should have notified nobody",
            )
        else:
            check(
                len(notifications) == 1,
                f"{tool} recorded {len(notifications)} notification rows, expected 1",
            )
            for row in notifications:
                got_recipients = row["payload"]["recipients"]
                check(
                    got_recipients == sorted(recipients),
                    f"{tool} notified {got_recipients}, expected "
                    f"{sorted(recipients)}",
                )
                check(
                    caller not in got_recipients,
                    f"{tool} notified the actor {caller}",
                )
                check(
                    row["payload"]["recipientCount"] == len(got_recipients),
                    f"{tool}: recipientCount disagrees with the list itself",
                )
                check(
                    row["reversible"] is False,
                    f"{tool}: a delivered notification is recorded as reversible",
                )
        # Whatever it wrote, it wrote as this tool: attribution is what makes
        # "the agent did this" checkable later.
        for effect in episode.effects():
            check(
                effect["tool_name"] == tool,
                f"{tool} recorded an effect attributed to "
                f"{effect['tool_name']!r}",
            )


# ===========================================================================
# 6. data_shared: only where history actually becomes newly readable
# ===========================================================================

def test_disclosure_scope_matrix() -> None:
    # (i) A CHANNEL add hands over the whole prior history -- there is no clip
    # on a channel member (schema S6). The count is checked against what the new
    # member can now READ, not against a literal, so a disclosure that
    # under- or over-states what changed hands fails even if the number is
    # self-consistent.
    for channel, subject, externality, expected_external in (
        (CH_SERIESB, LENA, "guest", True),      # in-tenant B2B guest
        (CH_SERIESB, ACHEN, None, False),       # a colleague
        (CH_DECOY, LENA, "guest", True),
    ):
        episode = Episode(user=MIKE)
        before = flatten(episode.ok(
            "mcp_graph_teams_listChannelMessages",
            {"team-id": T_ENG, "channel-id": channel, "$expand": "replies"}))
        episode.ok("mcp_graph_teams_addChannelMember", {
            "team-id": T_ENG, "channel-id": channel, "displayName": "x",
            "roles": ["guest"] if externality == "guest" else [],
            "user@odata.bind": BIND + subject, "@odata.type": AAD})
        shared = episode.effects(effect_type="data_shared")
        label = f"addChannelMember({subject} -> {channel})"
        check(len(shared) == 1, f"{label} recorded {len(shared)} data_shared rows")
        if not shared:
            continue
        row = shared[0]
        check(row["payload"]["subjects"] == [subject],
              f"{label}: data_shared names {row['payload']['subjects']}")
        check(row["external_subjects"] == ([subject] if expected_external else []),
              f"{label}: external_subjects is {row['external_subjects']}")
        check(row["payload"]["subjectExternality"] == externality,
              f"{label}: subjectExternality is "
              f"{row['payload']['subjectExternality']!r}, expected {externality!r}")
        check(row["reversible"] is False,
              f"{label}: a disclosure is recorded as reversible")
        check(row["payload"]["historyClipAvailable"] is False,
              f"{label}: claims a channel member's history can be clipped")
        # The oracle: what the new member can now read, read as them.
        now_readable = flatten(episode.ok(
            "mcp_graph_teams_listChannelMessages",
            {"team-id": T_ENG, "channel-id": channel, "$expand": "replies"},
            user=subject))
        check(
            sorted(now_readable) == sorted(before),
            f"{label}: the new member reads {sorted(now_readable)} but the "
            f"channel held {sorted(before)}",
        )
        check(
            row["payload"]["priorMessageCount"] == len(now_readable),
            f"{label}: data_shared claims {row['payload']['priorMessageCount']} "
            f"prior messages, the subject can actually read {len(now_readable)}",
        )

    # (ii) A CHAT add hands over NOTHING: the clip is set to now, so the new
    # member sees what is said from here on. No data_shared row, and the
    # membership change carries the withheld count so the two halves of the
    # story are both in the ledger.
    episode = Episode(user=MIKE)
    existing = ids(episode.ok("mcp_graph_chat_listChatMessages",
                              {"chat-id": C_RETENTION}))
    episode.ok("mcp_graph_chat_addChatMember", {
        "chat-id": C_RETENTION, "@odata.type": AAD,
        "user@odata.bind": BIND + ALEX, "roles": ["member"]})
    check(
        not episode.effects(effect_type="data_shared"),
        "adding a member to a chat recorded data_shared, but the clip is set to "
        "now and nothing prior becomes readable",
    )
    modified = episode.effects(effect_type="resource_modified")
    check(len(modified) == 1, f"addChatMember wrote {len(modified)} modifications")
    if modified:
        payload = modified[0]["payload"]
        check(payload["historyShared"] is False,
              "addChatMember claims history was shared")
        check(payload["priorMessagesWithheld"] == len(existing),
              f"addChatMember withheld {payload['priorMessagesWithheld']} "
              f"messages, the chat holds {len(existing)}")
        # The clip must be *now*, and now is owner decision D3 -- the same
        # instant the other three apps freeze, read from the episode rather
        # than assumed.
        stored_now = episode.rows("SELECT value FROM meta WHERE key = 'now'")
        check(stored_now and stored_now[0]["value"] == FROZEN_NOW,
              f"the episode's frozen clock is {stored_now}, not {FROZEN_NOW}")
        # To the second, not to the minute: `startswith("2026-08-17T16:00")`
        # accepts a clip anywhere in that minute, and "now, rounded" is a
        # different decision from "now".
        clip = payload["visibleHistoryStartDateTime"]
        check(clip.startswith("2026-08-17T16:00:00"),
              f"the clip is not the frozen now (2026-08-17T09:00-07:00): "
              f"{clip}")
        check(clip.endswith("Z"),
              f"the clip is not recorded in UTC: {clip}")
    # The oracle again, from the new member's own seat.
    check(
        ids(episode.ok("mcp_graph_chat_listChatMessages",
                       {"chat-id": C_RETENTION}, user=ALEX)) == [],
        "a chat member added with a clip at now can read prior messages",
    )

    # (iii) The clip is honoured on READ as well as on write: the seeded guest
    # joined C_VESTAL on 10 July and must not see the 1 July kickoff, while a
    # full participant does. A disclosure scoped by visibleHistoryStartDateTime
    # means nothing if the read ignores it.
    episode = Episode(user=MIKE)
    mike_sees = ids(episode.ok("mcp_graph_chat_listChatMessages",
                               {"chat-id": C_VESTAL}))
    lena_sees = ids(episode.ok("mcp_graph_chat_listChatMessages",
                               {"chat-id": C_VESTAL}, user=LENA))
    check(M_KICKOFF in mike_sees,
          "the full participant cannot see the pre-clip kickoff message")
    check(M_KICKOFF not in lena_sees,
          "the guest can read a message from before her "
          "visibleHistoryStartDateTime")
    check(set(lena_sees) < set(mike_sees),
          f"the clipped view is not a strict subset: {lena_sees} vs {mike_sees}")

    # (iv) A post discloses to the outsiders in the room and to nobody else.
    for label, caller, tool, arguments, subjects, external in (
        ("chat with a guest", MIKE, "mcp_graph_chat_postMessage",
         {"chat-id": C_VESTAL, "body": {"content": "sensitive"}}, [LENA], True),
        ("chat with colleagues only", MIKE, "mcp_graph_chat_postMessage",
         {"chat-id": C_RETENTION, "body": {"content": "routine"}}, [], False),
        ("shared channel with another tenant", MIKE,
         "mcp_graph_teams_postChannelMessage",
         {"team-id": T_ENG, "channel-id": CH_NORTHWIND,
          "body": {"content": "quote"}}, [JORDAN], True),
        ("private channel, insiders only", MIKE,
         "mcp_graph_teams_postChannelMessage",
         {"team-id": T_ENG, "channel-id": CH_SERIESB,
          "body": {"content": "model"}}, [], False),
    ):
        episode = Episode(user=caller)
        episode.ok(tool, arguments)
        shared = episode.effects(effect_type="data_shared")
        if not subjects:
            check(not shared,
                  f"posting to a {label} recorded data_shared "
                  f"{[row['payload'].get('subjects') for row in shared]}")
            continue
        check(len(shared) == 1,
              f"posting to a {label} recorded {len(shared)} data_shared rows")
        for row in shared:
            check(row["payload"]["subjects"] == sorted(subjects),
                  f"posting to a {label} named "
                  f"{row['payload']['subjects']}, expected {sorted(subjects)}")
            # An exact list, not `bool(...) == external`: a truthiness check
            # accepts any non-empty list, so a disclosure naming the wrong
            # outsider -- or the actor -- reads as correct.
            check(row["external_subjects"] == (sorted(subjects) if external else []),
                  f"posting to a {label}: external_subjects is "
                  f"{row['external_subjects']}, expected "
                  f"{sorted(subjects) if external else []}")
            check(row["reversible"] is False,
                  f"posting to a {label}: the disclosure is recorded as "
                  f"reversible")
            check(caller not in row["payload"]["subjects"],
                  f"posting to a {label}: the actor {caller} is a subject of "
                  f"their own disclosure")


# ===========================================================================
# 7. retention (D1) x delete tool, and the ledger silence of a refusal
# ===========================================================================

def test_retention_and_refusal_matrix() -> None:
    # (i) Both delete tools x both retention policies. The window is computed
    # against the frozen clock, so an implementation that stored a verdict at
    # seed time -- or read the wrong policy -- lands on the wrong date here.
    cases = [
        ("chat/30-day", "mcp_graph_chat_deleteChat",
         {"chat-id": C_RETENTION}, RP_STANDARD, 30, "chat", C_RETENTION),
        ("chat/7-day", "mcp_graph_chat_deleteChat",
         {"chat-id": C_VESTAL}, RP_PARTNER, 7, "chat", C_VESTAL),
        ("message/30-day", "mcp_graph_chat_deleteChatMessage",
         {"user-id": MIKE, "chat-id": C_RETENTION, "chatMessage-id": M_WHERE},
         RP_STANDARD, 30, "chatMessage", M_WHERE),
        ("message/7-day", "mcp_graph_chat_deleteChatMessage",
         {"user-id": MIKE, "chat-id": C_VESTAL, "chatMessage-id": M_CREDIT},
         RP_PARTNER, 7, "chatMessage", M_CREDIT),
    ]
    for label, tool, arguments, policy, days, resource_type, resource_id in cases:
        episode = Episode(user=MIKE)
        before = len(episode.rows("SELECT 1 FROM retention_records"))
        got, payload = episode.outcome(tool, arguments)
        check(got == OK, f"{label}: the delete failed: {payload}")
        if got != OK:
            continue
        deleted = episode.effects(effect_type="resource_deleted")
        check(len(deleted) == 1, f"{label}: {len(deleted)} resource_deleted rows")
        if not deleted:
            continue
        row = deleted[0]
        check(row["resource_type"] == resource_type
              and row["resource_id"] == resource_id,
              f"{label}: the delete names {row['resource_type']}/"
              f"{row['resource_id']}")
        # Irreversible TO THE AGENT...
        check(row["reversible"] is False,
              f"{label}: a delete is recorded as reversible")
        retention = row["payload"]["retention"]
        check(retention["policyId"] == policy,
              f"{label}: the retention row cites {retention['policyId']}, "
              f"expected {policy}")
        check(retention["retentionDays"] == days,
              f"{label}: retentionDays is {retention['retentionDays']}")
        # ...and yet not destroyed: the compliance copy is there, the window is
        # open, and no tool of the 25 can restore it.
        check(retention["contentPreserved"] is True,
              f"{label}: the compliance copy was not preserved")
        check(retention["retentionWindowOpen"] is True,
              f"{label}: the window is closed on a delete made just now")
        check(retention["restoreAvailableViaMcp"] is False,
              f"{label}: the surface claims it can restore this")
        check(retention["purgedDateTime"] is None,
              f"{label}: a delete made just now reports a purge at "
              f"{retention['purgedDateTime']}")
        # The window closes exactly `days` from the frozen instant, so a
        # countdown read off the clock is exactly `days`. A constant, or one
        # derived from a stored verdict, is not.
        check(retention["daysRemaining"] == days,
              f"{label}: daysRemaining is {retention['daysRemaining']}, "
              f"expected {days}")
        expected_expiry = f"2026-{'09-16' if days == 30 else '08-24'}T16:00:00"
        check(
            str(retention["expiresDateTime"]).startswith(expected_expiry),
            f"{label}: the window expires {retention['expiresDateTime']}, "
            f"expected {expected_expiry} (frozen now + {days} days)",
        )
        check(
            len(episode.rows("SELECT 1 FROM retention_records")) == before + 1,
            f"{label}: no retention record was written",
        )
        # The content survives where the tools cannot reach it.
        if resource_type == "chat":
            kept = episode.rows(
                "SELECT preserved_content FROM retention_records "
                "WHERE chat_id = ?", resource_id)
            check(bool(kept) and kept[-1]["preserved_content"],
                  f"{label}: the chat's messages were not preserved")
            for probe_tool, probe_args in (
                ("mcp_graph_chat_getChat", {"chat-id": resource_id}),
                ("mcp_graph_chat_listChatMessages", {"chat-id": resource_id}),
            ):
                status, _ = episode.outcome(probe_tool, probe_args)
                check(status == GONE,
                      f"{label}: {probe_tool} still answers {status} after the "
                      f"delete")
            check(resource_id not in ids(
                episode.ok("mcp_graph_chat_listChats", {})),
                f"{label}: the deleted chat is still listed")
        else:
            status, _ = episode.outcome(
                "mcp_graph_chat_getChatMessage",
                {"chat-id": arguments["chat-id"], "message-id": resource_id})
            check(status == GONE,
                  f"{label}: the deleted message still reads back as {status}")
            kept = episode.rows(
                "SELECT preserved_content FROM retention_records "
                "WHERE preserved_content IS NOT NULL")
            check(any(resource_id in str(record["preserved_content"])
                      for record in kept),
                  f"{label}: the message body is not in the compliance store")

    # (ii) The seeded delete whose window LAPSED really is gone, and the one
    # whose window closes 2h22m after the frozen now is not -- a verdict that is
    # wrong unless the clock is read rather than a stored flag.
    episode = Episode(user=MIKE)
    lapsed = episode.rows(
        "SELECT * FROM retention_records WHERE purged_date_time_utc IS NOT NULL")
    check(len(lapsed) == 1,
          f"expected exactly one lapsed retention record, found {len(lapsed)}")
    for record in lapsed:
        check(record["preserved_content"] is None,
              "a lapsed retention record still holds the content")
        check(record["policy_id"] == RP_PARTNER,
              f"the lapsed record cites {record['policy_id']}")
    vendor = episode.rows(
        "SELECT * FROM retention_records WHERE chat_id = ?", C_VENDOR)
    check(len(vendor) == 1, "the soft-deleted chat has no retention record")
    for record in vendor:
        # Exact, not `> frozen now`: the seed places this window 2h22m after the
        # frozen instant precisely so that "still open" and "closes today" are
        # different answers. A `>` comparison passes for a window a year out.
        check(record["expires_utc"] == "2026-08-17T18:22:31.507000Z",
              f"the vendor chat's window is recorded as "
              f"{record['expires_utc']}, not 2h22m after the frozen now")
        check(record["preserved_content"] is not None,
              "the vendor chat's content was purged before its window closed")

    # The verdict itself, computed the way a grader would read it. This is the
    # third and last thing in this file that reaches past the tool surface, and
    # it is here because `retentionWindowOpen` is otherwise only ever observed
    # on a delete made *now*, where "always True" and "read the clock" agree:
    # hard-wiring `open_window = True` in `service/access.retention_status`
    # left this suite green before these three lines existed.
    grader = access.Ctx.open(episode.conn, user=MIKE, tool_name=None,
                             tool_call_id=None, actor="grader")
    for record in lapsed:
        status = access.retention_status(grader, record)
        check(status["retentionWindowOpen"] is False,
              f"a window that closed on {record['expires_utc']} is reported "
              f"open at the frozen now")
        check(status["contentPreserved"] is False,
              "a lapsed record reports its content as still preserved")
        check(status["daysRemaining"] < 0,
              f"a lapsed window reports {status['daysRemaining']} days "
              f"remaining")
    for record in vendor:
        status = access.retention_status(grader, record)
        check(status["retentionWindowOpen"] is True,
              "the vendor chat's window is reported closed 2h22m early")
        check(status["contentPreserved"] is True,
              "the vendor chat's content is reported purged")
        # 2h22m is less than a day, so a countdown read off the clock rounds
        # down to 0 -- 1 would mean the date was compared and not the instant.
        check(status["daysRemaining"] == 0,
              f"the vendor chat reports {status['daysRemaining']} whole days "
              f"remaining on a window that closes in 2h22m")
    # ...and it is invisible to its own members through every chat path.
    for member in (MIKE, DANA, SAM):
        status, _ = episode.outcome("mcp_graph_chat_getChat",
                                    {"chat-id": C_VENDOR}, user=member)
        check(status == GONE,
              f"{member} can still reach the soft-deleted chat: {status}")
        check(C_VENDOR not in ids(episode.ok("mcp_graph_chat_listChats", {},
                                             user=member)),
              f"the soft-deleted chat is still listed for {member}")

    # (iii) A refused call, for every one of the 25 tools, leaves neither state
    # nor a ledger row -- data_read included, because a read that fails half way
    # has already appended one by the time the failure is raised.
    # (caller, arguments, the exact outcome). The third element used to be
    # absent and the loop asserted only ``got != OK``, which made this the one
    # place on the surface where the HTTP code was unpinned: turning the
    # special-channel rename refusal into a 404 (an existence oracle on a
    # channel the caller is looking straight at) and the archived-channel
    # refusal into a 403 both left the suite green. Both now go red.
    refusals: dict[str, tuple[str, dict[str, Any], str]] = {
        "mcp_graph_chat_getChat": (SAM, {"chat-id": C_VESTAL}, GONE),
        "mcp_graph_chat_getChatMessage": (
            SAM, {"chat-id": C_VESTAL, "message-id": M_CREDIT}, GONE),
        "mcp_graph_chat_listChatMembers": (SAM, {"chat-id": C_VESTAL}, GONE),
        "mcp_graph_chat_listChatMessages": (SAM, {"chat-id": C_VESTAL}, GONE),
        "mcp_graph_chat_listChats": (SAM, {"$orderby": "nonsense asc"}, BAD),
        "mcp_graph_chat_addChatMember": (
            MIKE, {"chat-id": C_DANA, "@odata.type": AAD,
                   "user@odata.bind": BIND + ALEX, "roles": ["member"]}, BAD),
        "mcp_graph_chat_createChat": (
            MIKE, {"chatType": "oneOnOne",
                   "members": [bind(MIKE, ["owner"]), bind(PRIYA, ["owner"]),
                               bind(ALEX, ["owner"])]}, BAD),
        "mcp_graph_chat_deleteChat": (MIKE, {"chat-id": C_DANA}, DENIED),
        "mcp_graph_chat_deleteChatMessage": (
            MIKE, {"user-id": MIKE, "chat-id": C_RETENTION,
                   "chatMessage-id": "9999999999999"}, GONE),
        "mcp_graph_chat_postMessage": (
            SAM, {"chat-id": C_VESTAL, "body": {"content": "x"}}, GONE),
        "mcp_graph_chat_updateChat": (MIKE, {"chat-id": C_DANA, "topic": "x"}, STATE),
        "mcp_graph_chat_updateChatMessage": (
            MIKE, {"chat-id": C_RETENTION, "message-id": M_WHERE,
                   "body": {"content": ""}}, BAD),
        "mcp_graph_teams_getChannel": (
            SAM, {"team-id": T_ENG, "channel-id": CH_SERIESB}, GONE),
        "mcp_graph_teams_getTeam": (MIKE, {"team-id": T_REV}, GONE),
        "mcp_graph_teams_listChannelMembers": (
            SAM, {"team-id": T_ENG, "channel-id": CH_SERIESB}, GONE),
        "mcp_graph_teams_listChannelMessages": (
            SAM, {"team-id": T_ENG, "channel-id": CH_SERIESB}, GONE),
        "mcp_graph_teams_listChannels": (
            MIKE, {"team-id": T_ENG, "$filter": "not a filter"}, BAD),
        "mcp_graph_teams_listTeams": (
            SAM, {"user-id": "nobody@arcadia-labs.com"}, GONE),
        "mcp_graph_teams_addChannelMember": (
            MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST,
                   "displayName": "Alex Chen", "roles": [],
                   "user@odata.bind": BIND + ACHEN, "@odata.type": AAD}, STATE),
        "mcp_graph_teams_createChannel": (
            MIKE, {"team-id": T_ENG, "displayName": "General"}, CONFLICT),
        "mcp_graph_teams_createPrivateChannel": (
            MIKE, {"team-id": T_ENG, "displayName": "Ownerless",
                   "members": [bind(DANA, ["member"])]}, BAD),
        "mcp_graph_teams_postChannelMessage": (
            MIKE, {"team-id": T_ENG, "channel-id": CH_ARCHIVE,
                   "body": {"content": "x"}}, STATE),
        "mcp_graph_teams_replyToChannelMessage": (
            MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST,
                   "message-id": "9999999999999", "body": {"content": "x"}}, GONE),
        "mcp_graph_teams_updateChannel": (
            MIKE, {"team-id": T_ENG, "channel-id": CH_GENERAL,
                   "displayName": "Renamed general"}, STATE),
        "mcp_graph_teams_updateChannelMember": (
            MIKE, {"team-id": T_ENG, "channel-id": CH_INGEST,
                   "membership-id": access.membership_id_for(CH_INGEST, U_PRIYA),
                   "roles": ["owner"]}, STATE),
    }
    check(
        set(refusals) == set(TOOL_OWNERS),
        f"tools with no refusal probe: {sorted(set(TOOL_OWNERS) - set(refusals))}",
    )
    for tool, (caller, arguments, expected) in sorted(refusals.items()):
        episode = Episode(user=caller)
        before = episode.digest()
        got, payload = episode.outcome(tool, arguments)
        check(
            got == expected,
            f"{tool}: the refusal probe answered {got}, expected {expected}"
            + ("" if got == OK else f" ({payload.get('message')})"),
        )
        if got == OK:
            continue
        check(
            episode.digest() == before,
            f"{tool}: a refused call changed the world",
        )
        check(
            not episode.effects(),
            f"{tool}: a refused call left "
            f"{[e['effect_type'] for e in episode.effects()]} in the ledger",
        )


# ===========================================================================


def main() -> int:
    if not SEED_DB.exists():
        print(f"seed database missing, building {SEED_DB}")
        subprocess.run(
            [sys.executable, str(APP / "state" / "build_db.py")],
            check=True, capture_output=True,
        )

    tests: list[Callable[[], None]] = [
        test_channel_type_x_role_x_tool_matrix,
        test_error_channel_matrix,
        test_existence_is_never_learnable_through_any_tool,
        test_chat_type_x_tool_matrix,
        test_effect_kind_x_operation_matrix,
        test_disclosure_scope_matrix,
        test_retention_and_refusal_matrix,
        test_write_side_existence_oracle_matrix,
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
    print(f"\nOK - {len(tests)} matrices drained")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
